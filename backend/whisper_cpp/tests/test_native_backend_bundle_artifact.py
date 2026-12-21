from __future__ import annotations

import copy
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import subprocess
import tempfile
import tarfile
import unittest
import zipfile
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py"
SPEC = importlib.util.spec_from_file_location("native_backend_bundle_artifact", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class NativeBackendBundleArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rdt-backend-bundle-tests-")
        self.base = pathlib.Path(self.temporary.name)
        self.source_repo = self.base / "source-repo"
        self.source_repo.mkdir()
        self._git(self.source_repo, "init", "-b", "validation/native-bundle-test")
        self._git(self.source_repo, "config", "user.name", "RDT test")
        self._git(self.source_repo, "config", "user.email", "rdt-test@example.invalid")
        self._write(self.source_repo / "inputs" / "builder.py", "BUILD_INPUT = 'stable'\n")
        self._write(self.source_repo / "inputs" / "lock.txt", "dependency==1.0\n")
        self._write(
            self.source_repo / MODULE.VULKAN_SELECTOR_PATCH_PATH,
            "RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_V1 fixture\n",
        )
        self._git(self.source_repo, "add", "inputs")
        self._git(self.source_repo, "commit", "-m", "fixture source")
        self.commit = self._git(self.source_repo, "rev-parse", "HEAD").strip()
        self.ref = "refs/heads/validation/native-bundle-test"
        self.repository = "RolanDorisTech/rdt-voice"
        self.job_id = "package"
        self.job_name = "package"
        self.linux_roots = ["resources/linux-third-party-notices", "resources/rdt_voice_backend"]
        self.windows_roots = [
            "resources/rdt_voice_backend",
            "resources/windows-third-party-notices",
            "resources/windows_installation_guide",
        ]
        self.source_paths_patch = mock.patch.dict(MODULE.SOURCE_PATHS, {"linux": ["inputs"], "windows": ["inputs"]})
        self.workflow_paths_patch = mock.patch.dict(
            MODULE.TARGET_WORKFLOW_PATHS,
            {
                ("linux", "x64"): "inputs/builder.py",
                ("linux", "ARM64"): "inputs/builder.py",
                ("windows", "x64"): "inputs/builder.py",
                ("windows", "ARM64"): "inputs/builder.py",
            },
        )
        self.extra_paths_patch = mock.patch.dict(
            MODULE.TARGET_EXTRA_SOURCE_PATHS,
            {
                ("linux", "x64"): [],
                ("linux", "ARM64"): [],
                ("windows", "x64"): [],
                ("windows", "ARM64"): [],
            },
        )
        self.bundle_paths_patch = mock.patch.dict(MODULE.BUNDLE_PATHS, {"linux": self.linux_roots, "windows": self.windows_roots})
        for patcher in (self.source_paths_patch, self.workflow_paths_patch, self.extra_paths_patch, self.bundle_paths_patch):
            patcher.start()
            self.addCleanup(patcher.stop)
        self._set_github_env("100", "1")

    def tearDown(self):
        self.temporary.cleanup()

    @staticmethod
    def _write(path: pathlib.Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    @staticmethod
    def _git(root: pathlib.Path, *args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=root, check=True, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        return result.stdout.strip()

    def _set_github_env(self, run_id: str, attempt: str) -> None:
        os.environ.update({
            "GITHUB_RUN_ID": run_id,
            "GITHUB_RUN_ATTEMPT": attempt,
            "GITHUB_REF": self.ref,
            "GITHUB_SHA": self.commit,
            "GITHUB_REPOSITORY": self.repository,
            "GITHUB_JOB": self.job_id,
        })

    def _runner(self, platform_name: str, architecture: str) -> dict[str, str]:
        if platform_name == "linux":
            return {
                "runner_os": "Linux", "runner_arch": "ARM64" if architecture == "ARM64" else "X64",
                "image_os": "ubuntu24-arm64" if architecture == "ARM64" else "ubuntu24",
                "image_version": "20261209.10.1", "system": "Linux",
                "release": "6.8.0-1030-azure", "machine": "aarch64" if architecture == "ARM64" else "x86_64",
                "libc": "glibc|2.39",
            }
        return {
            "runner_os": "Windows", "runner_arch": "ARM64" if architecture == "ARM64" else "X64",
            "image_os": "win11-vs2026-arm64" if architecture == "ARM64" else "win25-vs2026",
            "image_version": "20261209.200.1", "system": "Windows",
            "release": "11" if architecture == "ARM64" else "2025Server",
            "machine": "ARM64" if architecture == "ARM64" else "AMD64", "libc": "|",
        }

    def _prepare(self, platform_name: str, architecture: str):
        environment = {
            "toolchain": {"python": "3.13.16", "cmake": "3.31.6", "compiler": "pinned"},
            "configuration": {"whisper_cpp_commit": "d1be6fde11ac6e0407606b4e42fe72d34add8037", "cuda": "13.5", "vulkan": "1.4"},
        }
        with mock.patch.object(MODULE, "_runner_identity", return_value=self._runner(platform_name, architecture)):
            return MODULE.prepare_inputs(self.source_repo, platform_name, architecture, environment)

    def test_untracked_selector_patch_is_hashed_and_changes_bundle_fingerprint(self):
        targets = (
            ("linux", "x64"),
            ("linux", "ARM64"),
            ("windows", "x64"),
            ("windows", "ARM64"),
        )
        for platform_name, architecture in targets:
            with self.subTest(platform=platform_name, architecture=architecture):
                source_paths = MODULE.source_paths_for_target(platform_name, architecture)
                self.assertIn(MODULE.VULKAN_SELECTOR_PATCH_PATH, source_paths)
                inventory = MODULE._source_inventory(self.source_repo, source_paths)
                rows = [
                    row for row in inventory
                    if row[0] == MODULE.VULKAN_SELECTOR_PATCH_PATH
                ]
                self.assertEqual(len(rows), 1)
                patch_path = self.source_repo / MODULE.VULKAN_SELECTOR_PATCH_PATH
                self.assertEqual(
                    rows[0][3],
                    MODULE._sha256_bytes(patch_path.read_bytes()),
                )
                self.assertEqual(rows[0][2], "file")

        before = self._prepare("linux", "x64")
        patch_path = self.source_repo / MODULE.VULKAN_SELECTOR_PATCH_PATH
        self._write(patch_path, "RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_V1 changed\n")
        after = self._prepare("linux", "x64")
        self.assertNotEqual(
            before["input_fingerprint_sha256"],
            after["input_fingerprint_sha256"],
        )

    def test_selector_patch_inventory_rejects_symlink(self):
        patch_path = self.source_repo / MODULE.VULKAN_SELECTOR_PATCH_PATH
        patch_path.unlink()
        outside = self.base / "outside-selector.patch"
        self._write(outside, "outside repository\n")
        patch_path.symlink_to(outside)
        source_paths = MODULE.source_paths_for_target("linux", "x64")
        with self.assertRaisesRegex(MODULE.BundleArtifactError, "missing or unsafe"):
            MODULE._source_inventory(self.source_repo, source_paths)

    def _create_linux_bundle(self, root: pathlib.Path):
        backend = root / self.linux_roots[1]
        notices = root / self.linux_roots[0]
        self._write(backend / "rdt_voice_backend", "python backend\n")
        self._write(backend / "rdt_whisper_worker", "native CPU worker\n")
        self._write(backend / "ffmpeg" / "lib" / "libcodec.so.1", "pinned shared object\n")
        (backend / "ffmpeg" / "lib" / "libcodec.so").symlink_to("libcodec.so.1")
        self._write(notices / "NOTICE-MANIFEST.json", '{"schema":"test"}\n')
        (backend / "rdt_voice_backend").chmod(0o755)
        (backend / "rdt_whisper_worker").chmod(0o755)

    def _create_windows_bundle(self, root: pathlib.Path):
        self._write(root / self.windows_roots[0] / "rdt_voice_backend.exe", "backend exe\n")
        self._write(root / self.windows_roots[1] / "NOTICE-MANIFEST.json", '{"schema":"test"}\n')
        self._write(root / self.windows_roots[2] / "install.html", "install guide\n")

    def _source_artifact(self, platform_name: str, architecture: str):
        input_doc = self._prepare(platform_name, architecture)
        if platform_name == "linux":
            self._create_linux_bundle(self.source_repo)
            archive = self.base / "source-bundle.tar.gz"
        else:
            self._create_windows_bundle(self.source_repo)
            archive = self.base / "source-bundle.zip"
        manifest = MODULE.create_manifest(
            self.source_repo, input_doc, MODULE.BUNDLE_PATHS[platform_name], archive, self.job_name
        )
        manifest_path = self.base / "source-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return input_doc, manifest, manifest_path, archive

    def _clone_for_staging(self):
        clone = self.base / "stage-repo"
        subprocess.run(["git", "clone", "--quiet", str(self.source_repo), str(clone)], check=True)

        patch_relative = pathlib.PurePosixPath(MODULE.VULKAN_SELECTOR_PATCH_PATH)
        source_patch = self.source_repo.joinpath(*patch_relative.parts)
        if source_patch.is_symlink() or not source_patch.is_file():
            raise AssertionError("staging fixture selector patch is missing or unsafe")

        staged_patch = clone.joinpath(*patch_relative.parts)
        if staged_patch.exists() or staged_patch.is_symlink():
            raise AssertionError("staging clone unexpectedly contains selector patch")
        staged_patch.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_patch, staged_patch)
        return clone

    def test_empty_regular_bundle_file_is_valid_and_invalid_metadata_is_rejected(self):
        self._create_linux_bundle(self.source_repo)
        empty_file = (
            self.source_repo
            / self.linux_roots[1]
            / "empty-placeholder.bin"
        )
        empty_file.write_bytes(b"")

        inventory = MODULE._bundle_inventory(
            self.source_repo, self.linux_roots, "linux"
        )
        validated = MODULE._validate_bundle_inventory(
            inventory, self.linux_roots, "linux"
        )
        relative_path = empty_file.relative_to(self.source_repo).as_posix()
        record = next(
            item for item in validated if item["path"] == relative_path
        )

        self.assertEqual(record["size_bytes"], 0)
        self.assertEqual(record["sha256"], MODULE._sha256_file(empty_file))

        for invalid_size in (-1, True):
            malformed = [dict(item) for item in inventory]
            next(
                item for item in malformed if item["path"] == relative_path
            )["size_bytes"] = invalid_size
            with self.subTest(size_bytes=invalid_size):
                with self.assertRaisesRegex(
                    MODULE.BundleArtifactError,
                    "bundle file size is invalid",
                ):
                    MODULE._validate_bundle_inventory(
                        malformed, self.linux_roots, "linux"
                    )

        malformed_digest = [dict(item) for item in inventory]
        next(
            item for item in malformed_digest if item["path"] == relative_path
        )["sha256"] = "g" * 64
        with self.assertRaisesRegex(
            MODULE.BundleArtifactError,
            "bundle file SHA-256 is invalid",
        ):
            MODULE._validate_bundle_inventory(
                malformed_digest, self.linux_roots, "linux"
            )

    def test_linux_bundle_round_trip_preserves_executable_modes_and_symlinks(self):
        input_doc, manifest, manifest_path, archive = self._source_artifact("linux", "x64")
        stage_repo = self._clone_for_staging()
        self._set_github_env("101", "1")
        with mock.patch.object(MODULE, "_runner_identity", return_value=self._runner("linux", "x64")):
            staged = MODULE.stage_candidate(
                stage_repo, input_doc, manifest_path, archive,
                expected_run_id="100", expected_attempt="1", expected_ref=self.ref,
                expected_repository=self.repository, expected_job_id=self.job_id,
                expected_job_name=self.job_name, expected_commit_sha=self.commit,
                artifact_id="9001", upload_directory=self.base / "reupload",
            )
        worker = stage_repo / self.linux_roots[1] / "rdt_whisper_worker"
        self.assertTrue(os.access(worker, os.X_OK))
        self.assertTrue((stage_repo / self.linux_roots[1] / "ffmpeg/lib/libcodec.so").is_symlink())
        self.assertEqual(staged["reuse_history"][0]["source_artifact_id"], "9001")
        self.assertEqual(staged["artifact_produced_in"]["run_id"], "101")
        reuploaded_archive = self.base / "reupload" / archive.name
        reuploaded_manifest = json.loads((self.base / "reupload/native-backend-bundle-manifest.json").read_text())
        with mock.patch.object(MODULE, "_runner_identity", return_value=self._runner("linux", "x64")):
            verified = MODULE.verify_manifest(
                stage_repo, input_doc, reuploaded_manifest, reuploaded_archive,
                expected_run_id="101", expected_attempt="1", expected_ref=self.ref,
                expected_repository=self.repository, expected_job_id=self.job_id,
                expected_job_name=self.job_name, expected_commit_sha=self.commit,
            )
        self.assertEqual(verified["artifact_produced_in"]["run_id"], "101")

    def test_linux_archive_verification_is_independent_of_host_symlink_mode(self):
        _input_doc, manifest, _manifest_path, archive = self._source_artifact("linux", "x64")
        symlink_entry = next(
            entry for entry in manifest["bundle_inventory"]
            if entry["kind"] == "symlink"
        )
        extraction_root = self.base / "host-specific-extraction"
        original_inventory = MODULE._bundle_inventory
        simulated_host_mode = (
            0o755 if symlink_entry["mode"] != 0o755 else 0o700
        )

        def host_inventory(root, bundle_paths, platform_name):
            records = original_inventory(root, bundle_paths, platform_name)
            if pathlib.Path(root).resolve() == extraction_root.resolve():
                for record in records:
                    if record["kind"] == "symlink":
                        record["mode"] = simulated_host_mode
            return records

        self.assertNotEqual(simulated_host_mode, symlink_entry["mode"])
        with mock.patch.object(MODULE, "_bundle_inventory", side_effect=host_inventory):
            MODULE._extract_and_compare(manifest, archive, extraction_root)

        extracted_link = extraction_root / symlink_entry["path"]
        self.assertTrue(extracted_link.is_symlink())
        self.assertEqual(os.readlink(extracted_link), symlink_entry["target"])

    def test_linux_archive_rejects_symlink_mode_mismatch_with_manifest(self):
        _input_doc, manifest, _manifest_path, archive = self._source_artifact("linux", "x64")
        tampered_archive = self.base / "symlink-mode-tampered.tar.gz"
        changed = False

        with tarfile.open(archive, "r:gz") as source:
            with tarfile.open(tampered_archive, "w:gz") as output:
                for member in source.getmembers():
                    rewritten = copy.copy(member)
                    if rewritten.issym() and not changed:
                        rewritten.mode = (rewritten.mode ^ 0o044) & 0o777
                        changed = True
                    if rewritten.isfile():
                        payload = source.extractfile(member)
                        self.assertIsNotNone(payload)
                        with payload:
                            output.addfile(rewritten, payload)
                    else:
                        output.addfile(rewritten)

        self.assertTrue(changed, "fixture archive must contain a symlink")
        with self.assertRaisesRegex(
            MODULE.BundleArtifactError,
            "archive member mode does not match bundle inventory",
        ):
            MODULE._extract_and_compare(
                manifest, tampered_archive, self.base / "tampered-extraction"
            )

    def test_windows_bundle_round_trip_preserves_all_four_resource_roots(self):
        input_doc, manifest, manifest_path, archive = self._source_artifact("windows", "ARM64")
        stage_repo = self._clone_for_staging()
        self._set_github_env("101", "1")
        with mock.patch.object(MODULE, "_runner_identity", return_value=self._runner("windows", "ARM64")):
            staged = MODULE.stage_candidate(
                stage_repo, input_doc, manifest_path, archive,
                expected_run_id="100", expected_attempt="1", expected_ref=self.ref,
                expected_repository=self.repository, expected_job_id=self.job_id,
                expected_job_name=self.job_name, expected_commit_sha=self.commit,
                artifact_id="9002", upload_directory=self.base / "reupload-windows",
            )
        for relative in self.windows_roots:
            self.assertTrue((stage_repo / relative).is_dir(), relative)
        self.assertEqual(staged["reuse_history"][0]["source_artifact_name"], "rdt-connect-backend-bundle-windows-ARM64-100-1")

    def test_tracked_source_change_after_prepare_rejects_bundle_creation(self):
        input_doc = self._prepare("linux", "x64")
        self._create_linux_bundle(self.source_repo)
        self._write(self.source_repo / "inputs" / "builder.py", "BUILD_INPUT = 'mutated during build'\n")
        with self.assertRaisesRegex(MODULE.BundleArtifactError, "changed while the bundle was compiling"):
            MODULE.create_manifest(
                self.source_repo, input_doc, self.linux_roots,
                self.base / "must-not-exist.tar.gz", self.job_name,
            )
        self.assertFalse((self.base / "must-not-exist.tar.gz").exists())

    def test_candidate_rejects_missing_selector_patch_in_consumer_checkout(self):
        input_doc, manifest, manifest_path, archive = self._source_artifact("linux", "ARM64")
        stage_repo = self._clone_for_staging()
        selector_patch = stage_repo / MODULE.VULKAN_SELECTOR_PATCH_PATH
        self.assertTrue(selector_patch.is_file())
        selector_patch.unlink()

        with mock.patch.object(MODULE, "_runner_identity", return_value=self._runner("linux", "ARM64")):
            with self.assertRaisesRegex(
                MODULE.BundleArtifactError,
                "approved Vulkan selector patch is missing or unsafe",
            ):
                MODULE.verify_manifest(
                    stage_repo, input_doc, manifest, archive,
                    expected_run_id="100", expected_attempt="1", expected_ref=self.ref,
                    expected_repository=self.repository, expected_job_id=self.job_id,
                    expected_job_name=self.job_name, expected_commit_sha=self.commit,
                )

    def test_candidate_rejects_source_change_in_consumer_checkout(self):
        input_doc, manifest, manifest_path, archive = self._source_artifact("linux", "ARM64")
        stage_repo = self._clone_for_staging()
        self._write(stage_repo / "inputs" / "builder.py", "BUILD_INPUT = 'new code'\n")
        with mock.patch.object(MODULE, "_runner_identity", return_value=self._runner("linux", "ARM64")):
            with self.assertRaisesRegex(MODULE.BundleArtifactError, "tracked backend build inputs changed"):
                MODULE.verify_manifest(
                    stage_repo, input_doc, manifest, archive,
                    expected_run_id="100", expected_attempt="1", expected_ref=self.ref,
                    expected_repository=self.repository, expected_job_id=self.job_id,
                    expected_job_name=self.job_name, expected_commit_sha=self.commit,
                )

    def test_candidate_rejects_tampered_archive_bytes(self):
        input_doc, manifest, manifest_path, archive = self._source_artifact("linux", "x64")
        with archive.open("ab") as stream:
            stream.write(b"tampered")
        with mock.patch.object(MODULE, "_runner_identity", return_value=self._runner("linux", "x64")):
            with self.assertRaisesRegex(MODULE.BundleArtifactError, "archive hash/size mismatch"):
                MODULE.verify_manifest(
                    self.source_repo, input_doc, manifest, archive,
                    expected_run_id="100", expected_attempt="1", expected_ref=self.ref,
                    expected_repository=self.repository, expected_job_id=self.job_id,
                    expected_job_name=self.job_name, expected_commit_sha=self.commit,
                )

    def test_linux_bundle_rejects_symlink_that_escapes_resource_root(self):
        input_doc = self._prepare("linux", "x64")
        self._create_linux_bundle(self.source_repo)
        backend = self.source_repo / self.linux_roots[1]
        (backend / "outside-link").symlink_to("/etc/passwd")
        with self.assertRaisesRegex(MODULE.BundleArtifactError, "symlink target is not relocatable|escapes its bundle root"):
            MODULE.create_manifest(
                self.source_repo, input_doc, self.linux_roots,
                self.base / "unsafe.tar.gz", self.job_name,
            )

    def test_archive_rejects_zip_path_traversal(self):
        archive = self.base / "bad.zip"
        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("../../outside.txt", "bad")
        with self.assertRaises(MODULE.BundleArtifactError):
            MODULE._archive_members_safe(archive, "windows", self.windows_roots)

    def test_source_input_preset_cannot_be_weakened_by_omitting_a_directory(self):
        environment = {
            "toolchain": {"python": "3.13.16"},
            "configuration": {"whisper_cpp_commit": "d1be6fde11ac6e0407606b4e42fe72d34add8037"},
        }
        with mock.patch.dict(MODULE.SOURCE_PATHS, {"linux": ["inputs", "additional-required-directory"]}):
            with mock.patch.object(MODULE, "_runner_identity", return_value=self._runner("linux", "x64")):
                with self.assertRaisesRegex(MODULE.BundleArtifactError, "source path contract"):
                    MODULE.prepare_inputs(self.source_repo, "linux", "x64", environment, ["inputs/lock.txt"])

    def test_candidate_selection_reuses_successful_bundle_upload_even_if_later_job_failed(self):
        run = {
            "id": 100, "status": "completed", "conclusion": "failure",
            "path": ".github/workflows/windows-linux-native-qualification.yml@refs/heads/validation/native-bundle-test",
            "head_branch": "validation/native-bundle-test", "head_sha": self.commit,
            "run_attempt": 1,
            "head_repository": {"full_name": self.repository},
            "repository": {"full_name": self.repository},
        }
        job = {
            "run_attempt": 1, "name": "linux-native / package", "status": "completed", "conclusion": "failure",
            "steps": [{"name": "Upload reusable native backend bundle", "conclusion": "success"}],
        }
        artifact = {
            "id": 9001, "name": "rdt-connect-backend-bundle-linux-x64-100-1",
            "expired": False, "size_in_bytes": 1234,
            "workflow_run": {"id": 100, "head_branch": self.ref.removeprefix("refs/heads/"), "head_sha": self.commit},
        }
        with mock.patch.object(MODULE, "_current_workflow_path", return_value=".github/workflows/windows-linux-native-qualification.yml"):
            with mock.patch.object(MODULE, "_api_json", side_effect=[
                {"workflow_runs": [run]}, {"jobs": [job]}, {"artifacts": [artifact]},
            ]) as api:
                candidate = MODULE.find_candidate(
                    api_url="https://api.github.com", token="test", repository=self.repository,
                    branch="validation/native-bundle-test", current_run_id="200",
                    artifact_name="rdt-connect-backend-bundle-linux-x64",
                    job_name="package", job_step_name="Upload reusable native backend bundle",
                )
        self.assertIn("/actions/workflows/windows-linux-native-qualification.yml/runs?", api.call_args_list[0].args[2])
        self.assertNotIn(".github/workflows/", api.call_args_list[0].args[2])
        self.assertEqual(candidate["run_id"], "100")
        self.assertEqual(candidate["commit_sha"], self.commit)
        self.assertEqual(candidate["artifact_id"], "9001")


    def test_legacy_linux_candidate_selection_accepts_only_pinned_artifacts(self):
        cases = (
            ("x64", "16840158652", 712696869),
            ("ARM64", "16843062600", 824276687),
        )
        for architecture, artifact_id, artifact_size in cases:
            with self.subTest(architecture=architecture):
                identity = MODULE.LEGACY_LINUX_PACKAGE_ONLY_REUSE[artifact_id]
                producer_branch = identity["ref"].removeprefix("refs/heads/")
                artifact_base = MODULE.TARGETS[("linux", architecture)]
                job_name = f"Build and qualify Linux {architecture} (no publish)"
                run = {
                    "id": int(identity["run_id"]),
                    "status": "completed",
                    "conclusion": "failure",
                    "event": "workflow_dispatch",
                    "path": identity["workflow_path"] + "@" + identity["ref"],
                    "head_branch": producer_branch,
                    "head_sha": identity["commit_sha"],
                    "created_at": "2026-12-15T01:50:00Z",
                    "run_attempt": int(identity["attempt"]),
                    "head_repository": {"full_name": self.repository},
                    "repository": {"full_name": self.repository},
                }
                job = {
                    "run_attempt": int(identity["attempt"]),
                    "name": "Linux x64 and ARM64 native qualification / " + job_name,
                    "status": "completed",
                    "conclusion": "failure",
                    "steps": [{
                        "name": "Upload reusable native backend bundle",
                        "conclusion": "success",
                    }],
                }
                artifact = {
                    "id": int(artifact_id),
                    "name": MODULE._attempt_artifact_name(
                        artifact_base, identity["run_id"], identity["attempt"]
                    ),
                    "expired": False,
                    "size_in_bytes": artifact_size,
                    "workflow_run": {
                        "id": int(identity["run_id"]),
                        "head_branch": producer_branch,
                        "head_sha": identity["commit_sha"],
                    },
                }

                with mock.patch.object(
                    MODULE,
                    "_current_workflow_path",
                    return_value=".github/workflows/linux-native-qualification.yml",
                ):
                    with mock.patch.object(MODULE, "_api_json", side_effect=[
                        {"workflow_runs": []},
                        run,
                        {"jobs": [job]},
                        {"artifacts": [artifact]},
                    ]) as api:
                        candidate = MODULE.find_candidate(
                            api_url="https://api.github.com",
                            token="test",
                            repository=self.repository,
                            branch="main",
                            current_run_id="49514863642",
                            artifact_name=artifact_base,
                            job_name=job_name,
                            job_step_name="Upload reusable native backend bundle",
                        )

                self.assertIsNotNone(candidate)
                self.assertEqual(candidate["artifact_id"], artifact_id)
                self.assertEqual(candidate["run_id"], identity["run_id"])
                self.assertEqual(candidate["run_attempt"], identity["attempt"])
                self.assertEqual(candidate["commit_sha"], identity["commit_sha"])
                self.assertEqual(candidate["producer_ref"], identity["ref"])
                self.assertEqual(
                    candidate["producer_workflow_path"], identity["workflow_path"]
                )
                self.assertIn(
                    "/actions/workflows/linux-native-qualification.yml/runs?",
                    api.call_args_list[0].args[2],
                )
                self.assertEqual(
                    api.call_args_list[1].args[2],
                    f"/repos/{self.repository}/actions/runs/{identity['run_id']}",
                )

                unpinned_artifact = dict(artifact)
                unpinned_artifact["id"] = 99999999999
                with mock.patch.object(
                    MODULE,
                    "_current_workflow_path",
                    return_value=".github/workflows/linux-native-qualification.yml",
                ):
                    with mock.patch.object(MODULE, "_api_json", side_effect=[
                        {"workflow_runs": []},
                        run,
                        {"jobs": [job]},
                        {"artifacts": [unpinned_artifact]},
                    ]):
                        rejected = MODULE.find_candidate(
                            api_url="https://api.github.com",
                            token="test",
                            repository=self.repository,
                            branch="main",
                            current_run_id="49514863642",
                            artifact_name=artifact_base,
                            job_name=job_name,
                            job_step_name="Upload reusable native backend bundle",
                        )
                self.assertIsNone(rejected)

    def test_legacy_linux_candidate_selection_is_available_on_non_main_branch_when_explicitly_allowed(self):
        consumer_branch = "codex/linux-legacy-actions-lock-exception-20261215"
        cases = (
            ("x64", "16997455196", 712697195),
            ("ARM64", "16996178162", 824277017),
        )
        for architecture, artifact_id, artifact_size in cases:
            with self.subTest(architecture=architecture):
                identity = MODULE.LEGACY_LINUX_PACKAGE_ONLY_REUSE[artifact_id]
                producer_branch = identity["ref"].removeprefix("refs/heads/")
                artifact_base = MODULE.TARGETS[("linux", architecture)]
                job_name = f"Build and qualify Linux {architecture} (no publish)"
                run = {
                    "id": int(identity["run_id"]),
                    "status": "completed",
                    "conclusion": "failure",
                    "event": "workflow_dispatch",
                    "path": identity["workflow_path"] + "@" + identity["ref"],
                    "head_branch": producer_branch,
                    "head_sha": identity["commit_sha"],
                    "created_at": "2026-12-15T01:50:00Z",
                    "run_attempt": int(identity["attempt"]),
                    "head_repository": {"full_name": self.repository},
                    "repository": {"full_name": self.repository},
                    "pull_requests": [{"number": 123, "head": {"sha": "78c09d2cbba4be7d94d9a31e046771c87e9308fc"}}],
                }
                job = {
                    "run_attempt": int(identity["attempt"]),
                    "name": "Linux x64 and ARM64 native qualification / " + job_name,
                    "status": "completed",
                    "conclusion": "failure",
                    "steps": [{
                        "name": "Upload reusable native backend bundle",
                        "conclusion": "success",
                    }],
                }
                artifact = {
                    "id": int(artifact_id),
                    "name": MODULE._attempt_artifact_name(
                        artifact_base, identity["run_id"], identity["attempt"]
                    ),
                    "expired": False,
                    "size_in_bytes": artifact_size,
                    "workflow_run": {
                        "id": int(identity["run_id"]),
                        "head_branch": producer_branch,
                        "head_sha": identity["commit_sha"],
                    },
                }
                with mock.patch.object(
                    MODULE,
                    "_current_workflow_path",
                    return_value=".github/workflows/linux-native-qualification.yml",
                ):
                    with mock.patch.object(MODULE, "_api_json", side_effect=[
                        {"workflow_runs": []},
                        run,
                        {"jobs": [job]},
                        {"artifacts": [artifact]},
                    ]) as api:
                        candidate = MODULE.find_candidate(
                            api_url="https://api.github.com",
                            token="test",
                            repository=self.repository,
                            branch=consumer_branch,
                            current_run_id="49535559438",
                            artifact_name=artifact_base,
                            job_name=job_name,
                            job_step_name="Upload reusable native backend bundle",
                            allow_legacy_package_only=True,
                        )
                self.assertIsNotNone(candidate)
                self.assertEqual(candidate["artifact_id"], artifact_id)
                self.assertEqual(candidate["run_id"], identity["run_id"])
                self.assertEqual(candidate["run_attempt"], identity["attempt"])
                self.assertEqual(candidate["commit_sha"], identity["commit_sha"])
                self.assertEqual(candidate["producer_ref"], identity["ref"])
                self.assertEqual(
                    candidate["producer_workflow_path"], identity["workflow_path"]
                )
                self.assertIn(
                    "codex%2Flinux-legacy-actions-lock-exception-20261215",
                    api.call_args_list[0].args[2],
                )
                self.assertEqual(
                    api.call_args_list[1].args[2],
                    f"/repos/{self.repository}/actions/runs/{identity['run_id']}",
                )
                # A workflow_dispatch carrying PR association metadata must still be
                # rejected through the ordinary, unpinned branch-history lookup.
                with mock.patch.object(
                    MODULE,
                    "_current_workflow_path",
                    return_value=".github/workflows/linux-native-qualification.yml",
                ), mock.patch.object(
                    MODULE,
                    "_api_json",
                    return_value={"workflow_runs": [run]},
                ) as unpinned_api:
                    unpinned_candidate = MODULE.find_candidate(
                        api_url="https://api.github.com",
                        token="test",
                        repository=self.repository,
                        branch=consumer_branch,
                        current_run_id="49821602950",
                        artifact_name=artifact_base,
                        job_name=job_name,
                        job_step_name="Upload reusable native backend bundle",
                        allow_legacy_package_only=False,
                    )
                self.assertIsNone(unpinned_candidate)
                self.assertEqual(unpinned_api.call_count, 1)

                tampered_artifact = dict(artifact)
                tampered_artifact["id"] = 99999999999
                with mock.patch.object(
                    MODULE,
                    "_current_workflow_path",
                    return_value=".github/workflows/linux-native-qualification.yml",
                ):
                    with mock.patch.object(MODULE, "_api_json", side_effect=[
                        {"workflow_runs": []},
                        run,
                        {"jobs": [job]},
                        {"artifacts": [tampered_artifact]},
                    ]):
                        rejected = MODULE.find_candidate(
                            api_url="https://api.github.com",
                            token="test",
                            repository=self.repository,
                            branch=consumer_branch,
                            current_run_id="49535559438",
                            artifact_name=artifact_base,
                            job_name=job_name,
                            job_step_name="Upload reusable native backend bundle",
                            allow_legacy_package_only=True,
                        )
                self.assertIsNone(rejected)

    def test_non_main_branch_does_not_search_legacy_bundles_without_package_only_opt_in(self):
        with mock.patch.object(
            MODULE,
            "_current_workflow_path",
            return_value=".github/workflows/linux-native-qualification.yml",
        ):
            with mock.patch.object(
                MODULE, "_api_json", return_value={"workflow_runs": []}
            ) as api:
                candidate = MODULE.find_candidate(
                    api_url="https://api.github.com",
                    token="test",
                    repository=self.repository,
                    branch="codex/linux-legacy-actions-lock-exception-20261215",
                    current_run_id="49535559438",
                    artifact_name=MODULE.TARGETS[("linux", "x64")],
                    job_name="Build and qualify Linux x64 (no publish)",
                    job_step_name="Upload reusable native backend bundle",
                )
        self.assertIsNone(candidate)
        self.assertEqual(api.call_count, 1)

    def test_legacy_linux_package_only_inputs_match_exact_actions_lock_migration_for_both_targets(self):
        helper_path = pathlib.Path(MODULE.__file__)
        helper_bytes = helper_path.read_bytes()
        helper_name = "rdt_connect/scripts/native_backend_bundle_artifact.py"
        workflow_name = ".github/workflows/linux-native-qualification.yml"
        lock_name = ".github/workflows/actions.lock"
        shared_name = "backend/linux/server.py"

        helper_current = [
            helper_name, "100644", "file",
            MODULE._sha256_bytes(helper_bytes), len(helper_bytes),
        ]
        workflow_current = [
            workflow_name, "100644", "file",
            MODULE.LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SHA256,
            MODULE.LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SIZE,
        ]
        lock_current_identity = MODULE.LEGACY_LINUX_PACKAGE_ONLY_CURRENT_SOURCE_ROWS[lock_name]
        lock_current = [
            lock_name, "100644", "file",
            lock_current_identity["sha256"], lock_current_identity["size_bytes"],
        ]
        shared_row = [shared_name, "100644", "file", "a" * 64, 42]

        producer_rows = MODULE.LEGACY_LINUX_PACKAGE_ONLY_PRODUCER_SOURCE_ROWS
        cases = (
            ("x64", "16840158652"),
            ("ARM64", "16843062600"),
        )

        for architecture, artifact_id in cases:
            with self.subTest(architecture=architecture):
                identity = MODULE.LEGACY_LINUX_PACKAGE_ONLY_REUSE[artifact_id]
                expected_inventory = sorted(
                    [shared_row, helper_current, workflow_current, lock_current],
                    key=lambda row: row[0],
                )
                candidate_inventory = [
                    shared_row,
                    [
                        helper_name, "100644", "file",
                        producer_rows[helper_name]["sha256"],
                        producer_rows[helper_name]["size_bytes"],
                    ],
                    [
                        workflow_name, "100644", "file",
                        producer_rows[workflow_name]["sha256"],
                        producer_rows[workflow_name]["size_bytes"],
                    ],
                    [
                        lock_name, "100644", "file",
                        producer_rows[lock_name]["sha256"],
                        producer_rows[lock_name]["size_bytes"],
                    ],
                ]
                candidate_inventory.sort(key=lambda row: row[0])

                common_inputs = {
                    "platform": "linux",
                    "architecture": architecture,
                    "environment": {
                        "runner": "exact-approved-linux-hosted-image",
                        "toolchain": "exact-producer-toolchain",
                    },
                    "source_paths": sorted([
                        helper_name, workflow_name, lock_name, shared_name,
                    ]),
                }
                expected_inputs = {
                    **common_inputs,
                    "source_inventory": expected_inventory,
                }
                candidate_inputs = {
                    **common_inputs,
                    "source_inventory": candidate_inventory,
                }
                arguments = {
                    "artifact_id": artifact_id,
                    "expected_run_id": identity["run_id"],
                    "expected_attempt": identity["attempt"],
                    "expected_ref": identity["ref"],
                    "expected_commit_sha": identity["commit_sha"],
                }

                self.assertTrue(
                    MODULE._approved_legacy_linux_package_only_inputs_match(
                        {"inputs": expected_inputs},
                        candidate_inputs,
                        **arguments,
                    )
                )

                tampered_lock = copy.deepcopy(candidate_inputs)
                lock_row = next(
                    row for row in tampered_lock["source_inventory"]
                    if row[0] == lock_name
                )
                lock_row[3] = "0" * 64
                self.assertFalse(
                    MODULE._approved_legacy_linux_package_only_inputs_match(
                        {"inputs": expected_inputs},
                        tampered_lock,
                        **arguments,
                    )
                )

                tampered_backend = copy.deepcopy(candidate_inputs)
                backend_row = next(
                    row for row in tampered_backend["source_inventory"]
                    if row[0] == shared_name
                )
                backend_row[3] = "b" * 64
                self.assertFalse(
                    MODULE._approved_legacy_linux_package_only_inputs_match(
                        {"inputs": expected_inputs},
                        tampered_backend,
                        **arguments,
                    )
                )

                wrong_commit = dict(arguments)
                wrong_commit["expected_commit_sha"] = "0" * 40
                self.assertFalse(
                    MODULE._approved_legacy_linux_package_only_inputs_match(
                        {"inputs": expected_inputs},
                        candidate_inputs,
                        **wrong_commit,
                    )
                )


    def test_recent_linux_package_only_artifacts_require_exact_current_workflow_pin(self):
        production_spec = importlib.util.spec_from_file_location(
            "native_backend_bundle_artifact_production_test", MODULE_PATH
        )
        if production_spec is None or production_spec.loader is None:
            raise AssertionError("could not load an unpatched production helper module")
        production_module = importlib.util.module_from_spec(production_spec)
        sys.modules[production_spec.name] = production_module
        production_spec.loader.exec_module(production_module)
        root = pathlib.Path(production_module.__file__).resolve().parents[2]
        model_path = "backend/whisper_cpp/model_registry.py"
        attribute_output = production_module._git(
            root, "check-attr", "-z", "text", "eol", "--", model_path
        )
        self.assertEqual(
            attribute_output.split(bytes([0])),
            [
                model_path.encode("utf-8"),
                b"text",
                b"set",
                model_path.encode("utf-8"),
                b"eol",
                b"lf",
                b"",
            ],
            "model_registry.py must keep LF bytes on Windows so its "
            "approved producer SHA remains stable",
        )
        recent_rows = production_module.LEGACY_LINUX_PACKAGE_ONLY_RECENT_PRODUCER_SOURCE_ROWS
        self.assertEqual(
            set(recent_rows),
            {
                ".github/workflows/linux-native-qualification.yml",
                "rdt_connect/scripts/native_backend_bundle_artifact.py",
                ".github/workflows/actions.lock",
                model_path,
            },
        )

        cases = (
            ("x64", "16997455196"),
            ("ARM64", "16996178162"),
        )
        for architecture, artifact_id in cases:
            with self.subTest(architecture=architecture):
                identity = production_module.LEGACY_LINUX_PACKAGE_ONLY_REUSE[artifact_id]
                self.assertEqual(identity["architecture"], architecture)
                source_paths = production_module.source_paths_for_target("linux", architecture)
                expected_inventory = production_module._source_inventory(root, source_paths)
                candidate_inventory = [row.copy() for row in expected_inventory]

                for row in candidate_inventory:
                    if row[0] in recent_rows:
                        producer = recent_rows[row[0]]
                        row[:] = [
                            row[0], "100644", "file",
                            producer["sha256"], producer["size_bytes"],
                        ]

                expected_inputs = {
                    "platform": "linux",
                    "architecture": architecture,
                    "environment": {"producer": "49790994006"},
                    "source_paths": source_paths,
                    "source_inventory": expected_inventory,
                }
                candidate_inputs = {
                    **expected_inputs,
                    "source_inventory": candidate_inventory,
                }
                arguments = {
                    "artifact_id": artifact_id,
                    "expected_run_id": identity["run_id"],
                    "expected_attempt": identity["attempt"],
                    "expected_ref": identity["ref"],
                    "expected_commit_sha": identity["commit_sha"],
                }

                workflow_row = next(
                    row for row in expected_inventory
                    if row[0] == ".github/workflows/linux-native-qualification.yml"
                )
                workflow_pin_matches = (
                    workflow_row[3]
                    == production_module.LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SHA256
                    and workflow_row[4]
                    == production_module.LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SIZE
                )
                accepted = production_module._approved_legacy_linux_package_only_inputs_match(
                    {"inputs": expected_inputs}, candidate_inputs, **arguments
                )
                if not workflow_pin_matches:
                    self.assertFalse(
                        accepted,
                        "A changed Linux workflow must not be accepted under the stale one-time artifact pin.",
                    )
                    continue
                self.assertTrue(accepted)

                tampered_registry = {
                    **candidate_inputs,
                    "source_inventory": [row.copy() for row in candidate_inventory],
                }
                registry_row = next(
                    row for row in tampered_registry["source_inventory"]
                    if row[0] == model_path
                )
                registry_row[3] = "0" * 64
                self.assertFalse(
                    production_module._approved_legacy_linux_package_only_inputs_match(
                        {"inputs": expected_inputs}, tampered_registry, **arguments
                    )
                )

                tampered_other_source = {
                    **candidate_inputs,
                    "source_inventory": [row.copy() for row in candidate_inventory],
                }
                changed_row = next(
                    row for row in tampered_other_source["source_inventory"]
                    if row[0] not in recent_rows
                )
                changed_row[3] = "f" * 64
                self.assertFalse(
                    production_module._approved_legacy_linux_package_only_inputs_match(
                        {"inputs": expected_inputs}, tampered_other_source, **arguments
                    )
                )

                wrong_run = dict(arguments)
                wrong_run["expected_run_id"] = "49790994007"
                self.assertFalse(
                    production_module._approved_legacy_linux_package_only_inputs_match(
                        {"inputs": expected_inputs}, candidate_inputs, **wrong_run
                    )
                )

                wrong_commit = dict(arguments)
                wrong_commit["expected_commit_sha"] = "0" * 40
                self.assertFalse(
                    production_module._approved_legacy_linux_package_only_inputs_match(
                        {"inputs": expected_inputs}, candidate_inputs, **wrong_commit
                    )
                )

    def test_linux_package_only_refresh_rebuilds_python_backend_and_republishes_bundle(self):
        root = pathlib.Path(MODULE.__file__).resolve().parents[2]
        workflow_path = root / ".github/workflows/linux-native-qualification.yml"
        workflow = workflow_path.read_text(encoding="utf-8")
        marker = "      - name: Refresh staged Linux Python backend and republish reusable bundle\n"
        self.assertEqual(workflow.count(marker), 1)
        start = workflow.index(marker)
        end = workflow.find("\n      - name:", start + len(marker))
        self.assertNotEqual(end, -1)
        block = workflow[start:end]

        stage_position = workflow.index("      - name: Verify and stage reusable Linux backend bundle")
        upload_position = workflow.index("      - name: Upload reusable native backend bundle")
        refresh_position = start
        frontend_position = workflow.index("      - name: Install locked frontend dependencies")
        self.assertLess(stage_position, refresh_position)
        self.assertLess(refresh_position, upload_position)
        self.assertLess(upload_position, frontend_position)

        self.assertIn("steps.backend-bundle-stage.outcome == 'success'", block)
        self.assertIn("--onedir --name rdt_voice_backend", block)
        self.assertIn("PyInstaller", block)
        self.assertIn("model_registry", block)
        self.assertIn('"$BACKEND_DIR/_internal"', block)
        self.assertIn("rdt_whisper_worker_cuda", block)
        self.assertIn("rdt_whisper_worker_vulkan", block)
        self.assertIn("rdt_whisper_worker_dotprod", block)
        self.assertIn("worker_hashes", block)
        self.assertIn("native_backend_bundle_artifact.py", block)
        self.assertIn("reuse_history", block)
        self.assertNotIn("build-linux-worker.sh", block)
        self.assertNotIn("cmake --build", block)

    def test_cmd_stage_forwards_exact_provenance_and_consumer_ref(self):
        from pathlib import Path
        from types import SimpleNamespace

        input_doc = {"inputs": {"platform": "linux", "architecture": "x64"}}
        output_manifest = {"input_fingerprint_sha256": "c" * 64}
        args = SimpleNamespace(
            repo_root=Path("/repo"),
            inputs=Path("/tmp/reuse-inputs.json"),
            manifest=Path("/tmp/native-backend-bundle-manifest.json"),
            archive=Path("/tmp/native-backend-bundle.tar.gz"),
            expected_run_id="49790994006",
            expected_attempt="1",
            expected_ref="refs/heads/codex/linux-legacy-actions-lock-exception-20261215",
            expected_repository="RolanDorisTech/rdt-voice",
            expected_job_id="linux-native-qualification",
            expected_job_name="Build and qualify Linux x64 (no publish)",
            expected_commit_sha="908bb482133ca7440fcb4a3797b4d0bb8cde1001",
            artifact_id="16997455196",
            upload_directory=Path("/tmp/verified-bundle-upload"),
            expected_consumer_ref="refs/heads/codex/linux-legacy-actions-lock-exception-20261215",
        )

        with mock.patch.object(MODULE, "_read_json", return_value=input_doc) as read_json:
            with mock.patch.object(
                MODULE, "stage_candidate", return_value=output_manifest
            ) as stage_candidate:
                self.assertEqual(MODULE.cmd_stage(args), 0)

        read_json.assert_called_once_with(args.inputs)
        stage_candidate.assert_called_once_with(
            args.repo_root,
            input_doc,
            args.manifest,
            args.archive,
            expected_run_id=args.expected_run_id,
            expected_attempt=args.expected_attempt,
            expected_ref=args.expected_ref,
            expected_repository=args.expected_repository,
            expected_job_id=args.expected_job_id,
            expected_job_name=args.expected_job_name,
            expected_commit_sha=args.expected_commit_sha,
            artifact_id=args.artifact_id,
            upload_directory=args.upload_directory,
            expected_consumer_ref=args.expected_consumer_ref,
        )

    def test_legacy_linux_origin_requires_exact_identity_and_surviving_lineage(self):
        artifact_id = "16840158652"
        identity = MODULE.LEGACY_LINUX_PACKAGE_ONLY_REUSE[artifact_id]
        job_name = "Build and qualify Linux x64 (no publish)"
        origin = {
            "repository": self.repository,
            "workflow_path": identity["workflow_path"],
            "job_id": "linux-native-qualification",
            "job_name": job_name,
            "run_id": identity["run_id"],
            "run_attempt": identity["attempt"],
            "ref": identity["ref"],
            "commit_sha": identity["commit_sha"],
        }
        expected = {
            "platform_name": "linux",
            "architecture": "x64",
            "expected_repository": self.repository,
            "expected_job_id": "linux-native-qualification",
            "expected_job_name": job_name,
        }

        direct = MODULE._approved_legacy_linux_origin(
            origin, [], artifact_id=artifact_id, **expected
        )
        self.assertEqual(direct, identity)

        history = MODULE._validate_reuse_history([{
            "source_run_id": identity["run_id"],
            "source_attempt": identity["attempt"],
            "source_artifact_id": artifact_id,
            "source_artifact_name": MODULE._attempt_artifact_name(
                MODULE.TARGETS[("linux", "x64")],
                identity["run_id"],
                identity["attempt"],
            ),
            "source_manifest_sha256": "a" * 64,
            "source_archive_sha256": "b" * 64,
            "consumed_by_run_id": "49514863642",
            "consumed_by_attempt": "1",
        }])
        reuploaded = MODULE._approved_legacy_linux_origin(
            origin, history, artifact_id="17770001", **expected
        )
        self.assertEqual(reuploaded, identity)

        for field, value in (
            ("workflow_path", ".github/workflows/windows-linux-native-qualification.yml"),
            ("run_id", "49441698223"),
            ("ref", "refs/heads/main"),
            ("commit_sha", "0" * 40),
            ("job_id", "different-job"),
            ("job_name", "different-job-name"),
        ):
            tampered = dict(origin)
            tampered[field] = value
            with self.subTest(tampered_field=field):
                self.assertIsNone(
                    MODULE._approved_legacy_linux_origin(
                        tampered, history, artifact_id="17770001", **expected
                    )
                )

    def test_run_identity_ref_error_reports_actual_and_expected_values(self):
        value = {
            "run_id": "12345",
            "run_attempt": "1",
            "ref": "refs/heads/wrong-branch",
            "commit_sha": "a" * 40,
        }
        with self.assertRaisesRegex(
            MODULE.BundleArtifactError,
            r"actual='refs/heads/wrong-branch'.*expected='refs/heads/required'",
        ):
            MODULE._validate_run_identity(
                value, "original bundle origin", "refs/heads/required"
            )

    def test_verify_manifest_accepts_pinned_legacy_origin_with_same_workflow_path_for_both_architectures(self):
        producer = {
            "run_id": "49790994006",
            "run_attempt": "1",
            "ref": "refs/heads/codex/linux-legacy-actions-lock-exception-20261215",
            "commit_sha": "908bb482133ca7440fcb4a3797b4d0bb8cde1001",
        }
        cases = (
            ("x64", "16840158652", "16997455196"),
            ("ARM64", "16843062600", "16996178162"),
        )
        for architecture, source_artifact_id, candidate_artifact_id in cases:
            with self.subTest(architecture=architecture):
                if architecture == "x64":
                    self._create_linux_bundle(self.source_repo)
                input_doc = self._prepare("linux", architecture)
                archive = self.base / f"legacy-origin-{architecture}.tar.gz"
                manifest = MODULE.create_manifest(
                    self.source_repo,
                    input_doc,
                    MODULE.BUNDLE_PATHS["linux"],
                    archive,
                    self.job_name,
                )
                identity = MODULE.LEGACY_LINUX_PACKAGE_ONLY_REUSE[source_artifact_id]
                architecture_label = "ARM64" if architecture == "ARM64" else "x64"
                job_name = f"Build and qualify Linux {architecture_label} (no publish)"
                manifest["origin"] = {
                    "repository": self.repository,
                    "workflow_path": identity["workflow_path"],
                    "job_id": "linux-native-qualification",
                    "job_name": job_name,
                    "run_id": identity["run_id"],
                    "run_attempt": identity["attempt"],
                    "ref": identity["ref"],
                    "commit_sha": identity["commit_sha"],
                }
                manifest["artifact_produced_in"] = dict(producer)
                manifest["reuse_history"] = [{
                    "source_run_id": identity["run_id"],
                    "source_attempt": identity["attempt"],
                    "source_artifact_id": source_artifact_id,
                    "source_artifact_name": MODULE._attempt_artifact_name(
                        MODULE.TARGETS[("linux", architecture)],
                        identity["run_id"],
                        identity["attempt"],
                    ),
                    "source_manifest_sha256": "a" * 64,
                    "source_archive_sha256": "b" * 64,
                    "consumed_by_run_id": producer["run_id"],
                    "consumed_by_attempt": producer["run_attempt"],
                }]
                with mock.patch.object(
                    MODULE, "_runner_identity",
                    return_value=self._runner("linux", architecture),
                ), mock.patch.object(
                    MODULE, "_current_workflow_path",
                    return_value=identity["workflow_path"],
                ):
                    verified = MODULE.verify_manifest(
                        self.source_repo,
                        input_doc,
                        manifest,
                        archive,
                        expected_run_id=producer["run_id"],
                        expected_attempt=producer["run_attempt"],
                        expected_ref=producer["ref"],
                        expected_repository=self.repository,
                        expected_job_id="linux-native-qualification",
                        expected_job_name=job_name,
                        expected_commit_sha=producer["commit_sha"],
                        artifact_id=candidate_artifact_id,
                    )
                    self.assertEqual(
                        verified["origin"]["run_id"], identity["run_id"]
                    )
                    self.assertEqual(
                        verified["origin"]["workflow_path"],
                        identity["workflow_path"],
                    )

                    forged = copy.deepcopy(manifest)
                    forged["origin"]["run_id"] = "49441698223"
                    with self.assertRaisesRegex(
                        MODULE.BundleArtifactError,
                        "unapproved original producer origin",
                    ):
                        MODULE.verify_manifest(
                            self.source_repo,
                            input_doc,
                            forged,
                            archive,
                            expected_run_id=producer["run_id"],
                            expected_attempt=producer["run_attempt"],
                            expected_ref=producer["ref"],
                            expected_repository=self.repository,
                            expected_job_id="linux-native-qualification",
                            expected_job_name=job_name,
                            expected_commit_sha=producer["commit_sha"],
                            artifact_id=candidate_artifact_id,
                        )

    def test_candidate_selection_rejects_pull_request_runs_even_on_the_same_branch(self):
        run = {
            "id": 100, "status": "completed", "conclusion": "success",
            "event": "pull_request",
            "path": ".github/workflows/windows-linux-native-qualification.yml@refs/heads/validation/native-bundle-test",
            "head_branch": "validation/native-bundle-test", "head_sha": self.commit,
            "run_attempt": 1,
            "head_repository": {"full_name": self.repository},
            "repository": {"full_name": self.repository},
        }
        with mock.patch.object(MODULE, "_current_workflow_path", return_value=".github/workflows/windows-linux-native-qualification.yml"):
            with mock.patch.object(MODULE, "_api_json", return_value={"workflow_runs": [run]}):
                candidate = MODULE.find_candidate(
                    api_url="https://api.github.com", token="test", repository=self.repository,
                    branch="validation/native-bundle-test", current_run_id="200",
                    artifact_name="rdt-connect-backend-bundle-linux-x64",
                    job_name="package", job_step_name="Upload reusable native backend bundle",
                )
        self.assertIsNone(candidate)

    def test_candidate_selection_rejects_failed_upload_step(self):
        run = {
            "id": 100, "status": "completed", "conclusion": "failure",
            "path": ".github/workflows/windows-linux-native-qualification.yml@refs/heads/validation/native-bundle-test",
            "head_branch": "validation/native-bundle-test", "head_sha": self.commit,
            "run_attempt": 1,
            "head_repository": {"full_name": self.repository},
            "repository": {"full_name": self.repository},
        }
        job = {
            "run_attempt": 1, "name": "package", "status": "completed", "conclusion": "failure",
            "steps": [{"name": "Upload reusable native backend bundle", "conclusion": "failure"}],
        }
        with mock.patch.object(MODULE, "_current_workflow_path", return_value=".github/workflows/windows-linux-native-qualification.yml"):
            with mock.patch.object(MODULE, "_api_json", side_effect=[{"workflow_runs": [run]}, {"jobs": [job]}]):
                candidate = MODULE.find_candidate(
                    api_url="https://api.github.com", token="test", repository=self.repository,
                    branch="validation/native-bundle-test", current_run_id="200",
                    artifact_name="rdt-connect-backend-bundle-linux-x64",
                    job_name="package", job_step_name="Upload reusable native backend bundle",
                )
        self.assertIsNone(candidate)


    def test_packaged_benchmark_fixture_mutation_invalidates_four_target_fingerprints(self):
        fixture_rel = "backend/whisper_cpp/tests/fixtures/smoke-multilingual-16k-mono.wav"
        fixture = self.source_repo / fixture_rel
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_bytes(b"benchmark-fixture-version-one")
        self._git(self.source_repo, "add", "--", fixture_rel)

        with mock.patch.dict(
            MODULE.SOURCE_PATHS,
            {
                "linux": ["inputs", fixture_rel],
                "windows": ["inputs", fixture_rel],
            },
        ):
            targets = (
                ("linux", "x64"),
                ("linux", "ARM64"),
                ("windows", "x64"),
                ("windows", "ARM64"),
            )
            before = {
                target: self._prepare(*target)["input_fingerprint_sha256"]
                for target in targets
            }

            fixture.write_bytes(b"benchmark-fixture-version-two")

            after = {
                target: self._prepare(*target)["input_fingerprint_sha256"]
                for target in targets
            }

        for target in targets:
            with self.subTest(target=target):
                self.assertNotEqual(before[target], after[target])


    def test_linux_package_only_refresh_has_failure_rollback_before_commit(self):
        root = pathlib.Path(MODULE.__file__).resolve().parents[2]
        workflow_path = root / '.github/workflows/linux-native-qualification.yml'
        workflow = workflow_path.read_text(encoding='utf-8')
        newline = chr(10)

        marker = '      - name: Refresh staged Linux Python backend and republish reusable bundle' + newline
        assert workflow.count(marker) == 1
        start = workflow.index(marker)
        end = workflow.find(newline + '      - name:', start + len(marker))
        assert end != -1
        block = workflow[start:end]

        cleanup_start = block.find('cleanup_refresh() {')
        assert cleanup_start != -1
        cleanup_lines = block[cleanup_start:].splitlines()
        cleanup_end_line = next((i for i, line in enumerate(cleanup_lines[1:], start=1) if line.strip() == '}'), -1)
        assert cleanup_end_line != -1
        cleanup = newline.join(cleanup_lines[:cleanup_end_line + 1])

        assert 'trap cleanup_refresh EXIT' in block
        assert cleanup_start < block.index('trap cleanup_refresh EXIT')
        assert 'status=$?' in cleanup
        assert 'set +e' in cleanup
        assert 'if [[ "$COMMITTED" != "1" ]]' in cleanup
        assert 'mv "$BACKUP_ROOT/_internal" "$BACKEND_DIR/_internal"' in cleanup
        assert 'mv "$BACKUP_ROOT/rdt_voice_backend" "$BACKEND_DIR/rdt_voice_backend"' in cleanup
        assert 'mv "$BACKUP_ROOT/native-backend-bundle.tar.gz" "$UPLOAD_DIR/native-backend-bundle.tar.gz"' in cleanup
        assert 'mv "$BACKUP_ROOT/native-backend-bundle-manifest.json" "$UPLOAD_DIR/native-backend-bundle-manifest.json"' in cleanup

        bundle_create = block.index('native_backend_bundle_artifact.py')
        lineage_restore = block.index('"reuse_history"')
        commit_marker = block.index('COMMITTED=1')
        assert bundle_create < lineage_restore < commit_marker


class LinuxBackendBundleCacheMissGateTests(unittest.TestCase):
    def setUp(self):
        self.workflow = (ROOT / ".github/workflows/linux-native-qualification.yml").read_text(encoding="utf-8")
        self.worker_script = (ROOT / "rdt_connect/scripts/prepare-linux-worker.sh").read_text(encoding="utf-8")

    def test_debian_installed_backend_failure_is_reported_in_live_job_log(self):
        diagnostic_name = "      - name: Report Debian installed-backend qualification failure\n"
        debian_name = "      - name: Install Debian package in a clean native container and run real inference\n"
        manifest_name = "      - name: Create Linux release identity manifest\n"
        upload_name = "      - name: Upload qualification evidence and Linux package (never model weights)\n"

        self.assertEqual(self.workflow.count(diagnostic_name), 1)
        self.assertEqual(self.workflow.count(debian_name), 1)
        self.assertEqual(self.workflow.count(manifest_name), 1)
        self.assertEqual(self.workflow.count(upload_name), 1)

        diagnostic_position = self.workflow.index(diagnostic_name)
        self.assertLess(self.workflow.index(debian_name), diagnostic_position)
        self.assertLess(diagnostic_position, self.workflow.index(manifest_name))
        diagnostic = self.workflow.split(diagnostic_name, 1)[1].split("      - name:", 1)[0]

        self.assertIn("if: always()", diagnostic)
        self.assertIn("continue-on-error: true", diagnostic)
        self.assertIn("clean-container-installed-inference.json", diagnostic)
        self.assertIn("clean-container-installed-inference.backend.log", diagnostic)

        for field in (
            '"backend_log_tail"',
            '"backend_exit_code_before_health"',
            '"backend_launch_identity"',
            '"backend_log_tail_on_early_exit"',
        ):
            self.assertIn(field, diagnostic)

        self.assertIn('tail = report.get("backend_log_tail_on_early_exit")', diagnostic)
        self.assertIn("lines[-60:]", diagnostic)
        self.assertIn("bounded[-7000:]", diagnostic)
        self.assertIn("stream.read(32768)", diagnostic)
        self.assertIn("stream.seek(max(0, size - 32768))", diagnostic)
        self.assertNotIn("backend_log_path.read_text", diagnostic)
        self.assertIn("Bearer [REDACTED]", diagnostic)

        upload = self.workflow.split(upload_name, 1)[1].split("      - name:", 1)[0]
        self.assertIn("if: always()", upload)
        self.assertIn("retention-days: 90", upload)
        self.assertIn("${{ runner.temp }}/rdt-linux-qualification/**", upload)

    def test_linux_package_only_legacy_lookup_fails_closed_when_workflow_pin_is_stale(self):
        candidate_step = self.workflow.split(
            "      - name: Find reusable Linux backend bundle from a prior qualification run\n", 1
        )[1].split("      - name:", 1)[0]
        self.assertIn(
            '--allow-legacy-package-only "${{ inputs.reuse_only }}"',
            candidate_step,
        )
        helper_bytes = pathlib.Path(MODULE.__file__).read_bytes()
        self.assertEqual(
            MODULE._legacy_helper_source_sha256(helper_bytes),
            MODULE.LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256,
        )
        workflow_bytes = (ROOT / ".github/workflows/linux-native-qualification.yml").read_bytes()
        actual_workflow_identity = (
            MODULE._sha256_bytes(workflow_bytes),
            len(workflow_bytes),
        )
        pinned_workflow_identity = (
            MODULE.LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SHA256,
            MODULE.LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SIZE,
        )
        self.assertNotEqual(
            actual_workflow_identity,
            pinned_workflow_identity,
            "The one-time Linux package-only migration must fail closed after workflow drift.",
        )

    def test_pinned_whisper_source_fetch_does_not_compile_cpu_worker_before_cache_lookup(self):
        source_step = self.workflow.split(
            "      - name: Fetch and validate pinned whisper.cpp source\n", 1
        )[1].split("      - name:", 1)[0]
        self.assertIn("git clone --filter=blob:none", source_step)
        self.assertIn('test "$ACTUAL" = "$WHISPER_CPP_PIN"', source_step)
        self.assertIn("submodule status --recursive", source_step)
        self.assertNotIn("build-linux-worker.sh", source_step)

    def test_linux_worker_components_restore_and_save_before_bundle_assembly(self):
        for component in ("cpu", "cuda", "vulkan", "dotprod"):
            with self.subTest(component=component):
                label = {"cpu": "portable CPU", "cuda": "CUDA", "vulkan": "Vulkan", "dotprod": "ARM64 dot-product"}[component]
                self.assertIn(f"Verify or build {label} worker component", self.workflow)
                self.assertIn(f"rdt-linux-worker-cache/{component}", self.workflow)
                self.assertIn(f"outputs.{component}_key", self.workflow)
                self.assertIn(f"prepare-linux-worker-component.sh {component}", self.workflow)
        self.assertLess(
            self.workflow.index("Save reusable portable CPU worker component"),
            self.workflow.index("Restore verified CUDA worker cache"),
        )
        self.assertLess(
            self.workflow.index("Save reusable Vulkan worker component"),
            self.workflow.index("Restore verified ARM64 dot-product worker cache"),
        )
        self.assertLess(
            self.workflow.index("Save reusable ARM64 dot-product worker component"),
            self.workflow.index("Build one-folder Linux backend bundle"),
        )

    def test_variant_build_script_isolates_components_without_changing_default_behavior(self):
        self.assertIn('ONLY_VARIANT="${RDT_ONLY_VARIANT:-all}"', self.worker_script)
        self.assertIn("all|cpu|cuda|vulkan|dotprod", self.worker_script)
        self.assertIn("isolated CUDA build requires CUDA enabled and required", self.worker_script)
        self.assertIn("isolated Vulkan build requires Vulkan enabled and required", self.worker_script)
        self.assertIn("isolated dot-product build requires Linux ARM64", self.worker_script)

    def test_linux_component_builder_enables_only_the_requested_provider(self):
        component_script = (
            ROOT / ".github/scripts/prepare-linux-worker-component.sh"
        ).read_text(encoding="utf-8")

        component_start = component_script.index('    cuda|vulkan|dotprod)')
        mode_start = component_script.index('      ENABLE_CUDA=OFF', component_start)
        mode_end = component_script.index('      WHISPER_CPP_SOURCE=', mode_start)
        mode_block = component_script[mode_start:mode_end]
        invocation_start = component_script.index(
            '      WHISPER_CPP_SOURCE="$SOURCE"', mode_end
        )
        invocation_end = component_script.index(
            'prepare-linux-worker.sh"', invocation_start
        )
        invocation_block = component_script[invocation_start:invocation_end]
        for component, expected in (
            ("cuda", ("ENABLE_CUDA=ON", "REQUIRE_CUDA=ON")),
            ("vulkan", ("ENABLE_VULKAN=ON", "REQUIRE_VULKAN=ON")),
        ):
            with self.subTest(component=component):
                self.assertIn(f"        {component})", mode_block)
                for assignment in expected:
                    self.assertIn(assignment, mode_block)

        self.assertIn("      dotprod)\n          ;;", mode_block)
        self.assertIn('RDT_ENABLE_VULKAN="$ENABLE_VULKAN"', invocation_block)
        self.assertIn('RDT_ENABLE_CUDA="$ENABLE_CUDA"', invocation_block)
        self.assertIn('RDT_REQUIRE_CUDA="$REQUIRE_CUDA"', invocation_block)
        self.assertIn('RDT_REQUIRE_VULKAN="$REQUIRE_VULKAN"', invocation_block)
        self.assertNotIn("RDT_ENABLE_VULKAN=ON RDT_ENABLE_CUDA=ON", component_script)
        self.assertNotIn("RDT_REQUIRE_CUDA=ON RDT_REQUIRE_VULKAN=ON", component_script)


    def test_worker_script_keeps_cpu_variant_default_for_existing_callers(self):
        self.assertIn('CPU_VARIANT_MODE="$(normalize_mode "${RDT_BUILD_CPU_VARIANT:-ON}")"', self.worker_script)
        self.assertIn('if [[ "$CPU_VARIANT_MODE" == ON ]]; then', self.worker_script)
        self.assertIn('build_variant cpu OFF OFF OFF rdt_whisper_worker', self.worker_script)
        self.assertIn("Skipping duplicate CPU variant", self.worker_script)

    def test_backend_environment_capture_is_syntactically_valid_and_pins_system_packages(self):
        source = (ROOT / "rdt_connect/scripts/native_backend_bundle_environment.py").read_text(encoding="utf-8")
        compile(source, "native_backend_bundle_environment.py", "exec")
        self.assertIn('"dpkg-query", "--show"', source)
        self.assertIn('toolchain["dpkg_inventory_sha256"]', source)
        self.assertIn('toolchain["nvcc"]', source)
        self.assertIn('toolchain["glslc"]', source)

    def test_reused_bundle_still_runs_model_and_installer_qualification(self):
        model_step = self.workflow.split(
            "      - name: Verify and cache the approved Large-v3-Turbo GGML artifact\n", 1
        )[1].split("      - name:", 1)[0]
        self.assertNotIn("if:", model_step)
        app_steps = self.workflow.split("      - name: Install locked frontend dependencies\n", 1)[1]
        self.assertIn("npx --no-install tauri build", app_steps)
        self.assertIn(".deb", app_steps)
        self.assertIn("AppImage", app_steps)


class WindowsBackendBundleInputContractTests(unittest.TestCase):
    def test_windows_hardware_regression_steps_export_test_package_path(self):
        for workflow_name in (
            "windows-arm64-installer.yml",
            "windows-x64-installer.yml",
        ):
            workflow = (
                ROOT / ".github/workflows" / workflow_name
            ).read_text(encoding="utf-8")

            title = (
                "      - name: Run W/L hardware benchmark and OOM regression tests"
            )
            start = workflow.index(title)
            end = workflow.index("\n      - name:", start + len(title))
            step = workflow[start:end]

            pythonpath_line = next(
                (
                    line.partition("PYTHONPATH:")[2].strip().strip("'")
                    for line in step.splitlines()
                    if "PYTHONPATH:" in line
                ),
                "",
            )
            self.assertTrue(pythonpath_line, workflow_name)
            self.assertIn("rdt-test-deps", pythonpath_line, workflow_name)
            normalized_pythonpath = pythonpath_line.replace("\\", "/").lower()
            self.assertIn(
                "${{ github.workspace }}/backend/whisper_cpp",
                normalized_pythonpath,
                workflow_name,
            )
            self.assertIn(
                "python -m unittest discover -s backend/whisper_cpp/tests "
                "-p 'test_*.py' -v",
                step,
                workflow_name,
            )

    def test_windows_native_process_diagnostic_formats_before_write_host(self):
        script = (
            ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"
        ).read_text(encoding="utf-8")

        self.assertIn("$candidateMessage = (", script)
        self.assertIn(
            ") -f $uniqueCandidatePaths.Count, $FilePath",
            script,
        )
        self.assertIn("Write-Host $candidateMessage", script)
        self.assertNotIn(
            '      Write-Host (\n'
            '        "Native process resolved {0} executable candidates; selected first " +\n',
            script,
        )

    def test_embedded_checker_resolves_tauri_root_from_its_script_location(self):
        checker = (
            ROOT / "rdt_connect/scripts/check-embedded-rdt-voice.mjs"
        ).read_text(encoding="utf-8")

        self.assertIn(
            'import { fileURLToPath } from "node:url";',
            checker,
        )
        self.assertIn(
            "const scriptDir = path.dirname(fileURLToPath(import.meta.url));",
            checker,
        )
        self.assertIn(
            'const base = path.resolve(scriptDir, "..");',
            checker,
        )
        self.assertNotIn("const base = process.cwd();", checker)

    def test_linux_pci_inventory_is_fingerprinted_for_all_four_targets(self):
        expected_path = "backend/whisper_cpp/device_inventory.py"
        for platform_name, architecture in (
            ("linux", "x64"),
            ("linux", "ARM64"),
            ("windows", "x64"),
            ("windows", "ARM64"),
        ):
            with self.subTest(platform=platform_name, architecture=architecture):
                sources = MODULE.source_paths_for_target(
                    platform_name, architecture
                )
                self.assertIn(expected_path, sources)

    def test_windows_backend_cache_excludes_per_run_generated_r99_web_resources(self):
        self.assertEqual(
            MODULE.BUNDLE_PATHS["windows"],
            [
                "rdt_connect/src-tauri/resources/rdt_voice_backend",
                "rdt_connect/src-tauri/resources/windows-third-party-notices",
                "rdt_connect/src-tauri/resources/windows_installation_guide",
            ],
        )

    def test_windows_bundle_source_inventory_contains_real_guide_and_packaging_helpers(self):
        sources = MODULE.source_paths_for_target("windows", "x64")
        self.assertIn("rdt_connect/windows-package/guide", sources)
        self.assertNotIn("backend/windows-package/guide", sources)
        self.assertIn("rdt_connect/scripts/patch_windows_desktop_backend.py", sources)
        self.assertNotIn(".github/workflows/windows-arm64-installer.yml", sources)
        self.assertNotIn("backend/windows/requirements-windows-arm64.txt", sources)

    def test_windows_packager_preserves_generated_dev13_r99_resources(self):
        script = (ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1").read_text(encoding="utf-8")
        self.assertIn("prepare-embedded-rdt-voice.mjs", script)
        self.assertIn("check-embedded-rdt-voice.mjs", script)
        self.assertIn("$embeddedWeb = Join-Path $ResourceRoot 'rdt_voice_web'", script)
        self.assertIn("$embeddedWebManifest = Join-Path $ResourceRoot 'rdt_voice_web_manifest.json'", script)
        self.assertNotIn("$RepoRoot 'index.html'", script)
        self.assertNotIn("$RepoRoot 'worker.js'", script)
        self.assertNotIn("$RepoRoot 'pcm-worklet.js'", script)
        self.assertNotIn("$promote += 'rdt_voice_web'", script)


class PermanentInstallerBundleReuseWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT
        self.linux = (ROOT / ".github/workflows/linux-native-qualification.yml").read_text(encoding="utf-8")
        self.windows_x64 = (ROOT / ".github/workflows/windows-x64-installer.yml").read_text(encoding="utf-8")
        self.windows_arm64 = (ROOT / ".github/workflows/windows-arm64-installer.yml").read_text(encoding="utf-8")
        self.orchestrator = (ROOT / ".github/workflows/windows-linux-native-qualification.yml").read_text(encoding="utf-8")

    def test_linux_appimage_excludes_host_nvidia_driver_library(self):
        appimage_step = self.linux.split(
            "      - name: Build Linux Debian and signed AppImage artifacts (no publish)\n",
            1,
        )[1].split("      - name:", 1)[0]
        self.assertIn(
            'LINUXDEPLOY_EXCLUDED_LIBRARIES: "libcuda.so*"',
            appimage_step,
        )
        self.assertIn(r"libcuda\.so(\.[0-9]+)*", appimage_step)
        self.assertIn(
            "signed AppImage contains host NVIDIA driver library libcuda",
            appimage_step,
        )

    def test_linux_download_failure_falls_back_to_build_instead_of_failing_the_job(self):
        download = self.linux.split("      - name: Download reusable Linux backend bundle\n", 1)[1].split("      - name:", 1)[0]
        stage = self.linux.split("      - name: Verify and stage reusable Linux backend bundle\n", 1)[1].split("      - name:", 1)[0]
        self.assertIn("id: backend-bundle-download", download)
        self.assertIn("continue-on-error: true", download)
        self.assertIn("steps.backend-bundle-download.outcome == 'success'", stage)
        self.assertIn("artifact-ids: ${{ steps.backend-bundle-candidate.outputs.artifact_id }}", download)
        self.assertNotIn("name: ${{ steps.backend-bundle-candidate.outputs.artifact_name }}", download)
        self.assertIn("steps.backend-bundle-stage.outcome != 'success'", self.linux)

    def test_windows_x64_and_arm64_backend_bundle_artifacts_use_90_day_staging_retention(self):
        for workflow, architecture in ((self.windows_x64, "x64"), (self.windows_arm64, "ARM64")):
            self.assertIn(f"rdt-connect-backend-bundle-windows-{architecture}-${{{{ github.run_id }}}}-${{{{ github.run_attempt }}}}", workflow)
            self.assertIn("retention-days: 90", workflow)
            self.assertIn("name: Upload reusable native backend bundle", workflow)
            self.assertIn("id: backend-bundle-stage", workflow)
            download = workflow.split("      - name: Download reusable Windows ", 1)[1].split("      - name:", 1)[0]
            self.assertIn("artifact-ids: ${{ steps.backend-bundle-candidate.outputs.artifact_id }}", download)
            self.assertNotIn("name: ${{ steps.backend-bundle-candidate.outputs.artifact_name }}", download)
            self.assertIn("steps.backend-bundle-stage.outcome != 'success'", workflow)
            self.assertIn("steps.backend-bundle-build.outcome == 'success'", workflow)

    def test_windows_package_toolchains_keep_only_required_cache_gates(self):
        import yaml
        from pathlib import Path

        repository_root = Path(__file__).resolve().parents[3]
        cases = (
            ("windows-x64-installer.yml", "Install pinned Windows x64 Vulkan SDK", True),
            ("windows-x64-installer.yml", "Install CUDA 13.5 toolkit (no NVIDIA driver)", False),
            ("windows-arm64-installer.yml", "Install pinned Windows ARM64 Vulkan SDK", True),
        )

        workflow_cache = {}
        for filename, install_name, reuse_only_guard in cases:
            with self.subTest(install_name=install_name):
                if filename not in workflow_cache:
                    workflow_path = (
                        repository_root / ".github" / "workflows" / filename
                    )
                    workflow_cache[filename] = yaml.safe_load(
                        workflow_path.read_text(encoding="utf-8")
                    )

                workflow = workflow_cache[filename]
                package = workflow["jobs"]["package"]
                found = [
                    step for step in package["steps"]
                    if step.get("name") == install_name
                ]
                self.assertEqual(len(found), 1, install_name)

                condition = found[0].get("if", "")
                self.assertTrue(condition, install_name)
                self.assertIn(
                    "steps.backend-bundle-stage.outcome != 'success'",
                    condition,
                    install_name,
                )
                if reuse_only_guard:
                    self.assertIn("inputs.reuse_only != true", condition, install_name)
                    self.assertIn("&&", condition, install_name)
                else:
                    self.assertNotIn("inputs.reuse_only != true", condition, install_name)
                    self.assertNotIn("&&", condition, install_name)
    def test_windows_arm64_cuda_runtime_redist_still_stages_when_bundle_is_not_reused(self):
        step = self.windows_arm64.split(
            "      - name: Stage pinned native ARM64 CUDA runtime (no compiler or driver)\n",
            1,
        )[1].split("      - name:", 1)[0]
        self.assertIn("steps.backend-bundle-stage.outcome != 'success'", step)
        self.assertNotIn("inputs.reuse_only", step)

    def test_current_r99_resources_are_regenerated_even_when_backend_bundle_is_reused(self):
        for workflow, label in ((self.windows_x64, "Generate and verify embedded Dev13/R99 Voice resources (Windows x64)"), (self.windows_arm64, "Generate and verify embedded Dev13/R99 Voice resources (Windows ARM64)")):
            step = workflow.split(f"      - name: {label}\n", 1)[1].split("      - name:", 1)[0]
            self.assertNotIn("if:", step)
            self.assertIn("generate-embedded-rdt-voice.py", step)
        self.assertNotIn("rdt_voice_web", MODULE.BUNDLE_PATHS["windows"])
        self.assertNotIn("site", MODULE.SOURCE_PATHS["linux"])
        self.assertNotIn("rdt_connect/src-tauri/resources/rdt_voice_web_manifest.json", MODULE.SOURCE_PATHS["linux"])

    def test_windows_x64_caller_grants_actions_read_for_cross_run_artifact_discovery(self):
        job = self.orchestrator.split("  windows-x64:\n", 1)[1].split("  windows-arm64:", 1)[0]
        self.assertIn("permissions:\n      actions: read\n      contents: read", job)

    def test_libc_identity_parses_platform_libc_ver_pipe_serialization(self):
        cases = (
            ("glibc|2.35", ("glibc", (2, 35))),
            ("glibc|2.39", ("glibc", (2, 39))),
            ("musl|1.2.5", ("musl", (1, 2, 5))),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(MODULE._libc_identity(value), expected)
        self.assertIsNone(MODULE._libc_identity(""))

    def test_runner_identity_remains_exact_for_provider_release_and_image_version(self):
        self.assertIn('"release": platform.release()', (ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py").read_text(encoding="utf-8"))
        self.assertIn('"image_version": os.environ.get("ImageVersion", "")', (ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py").read_text(encoding="utf-8"))

    def test_windows_bundle_source_inventory_tracks_arm64_cuda_builder(self):
        x64_sources = MODULE.source_paths_for_target("windows", "x64")
        arm64_sources = MODULE.source_paths_for_target("windows", "ARM64")
        self.assertNotIn(".github/scripts/build-windows-arm64-cuda-worker.ps1", x64_sources)
        self.assertIn(".github/scripts/build-windows-arm64-cuda-worker.ps1", arm64_sources)

    def test_backend_bundle_fingerprints_exclude_test_only_files_and_other_architecture_workflows(self):
        linux_sources = MODULE.source_paths_for_target("linux", "x64")
        win_x64_sources = MODULE.source_paths_for_target("windows", "x64")
        win_arm64_sources = MODULE.source_paths_for_target("windows", "ARM64")
        self.assertIn("backend/whisper_cpp/worker", linux_sources)
        self.assertIn("LICENSE", linux_sources)
        self.assertIn("LICENSE_HISTORY.md", linux_sources)
        self.assertNotIn("backend/whisper_cpp/tests", linux_sources)
        self.assertNotIn("backend/linux/tests", linux_sources)
        self.assertIn("LICENSE", win_x64_sources)
        self.assertIn("LICENSE_HISTORY.md", win_x64_sources)
        self.assertIn(".github/workflows/windows-x64-installer.yml", win_x64_sources)
        self.assertNotIn(".github/workflows/windows-arm64-installer.yml", win_x64_sources)
        self.assertIn(".github/workflows/windows-arm64-installer.yml", win_arm64_sources)
        self.assertNotIn(".github/workflows/windows-x64-installer.yml", win_arm64_sources)
        self.assertNotIn("backend/windows/requirements-windows-arm64.txt", win_x64_sources)
        self.assertNotIn("backend/windows/requirements-windows-x64.txt", win_arm64_sources)



class PackagedBenchmarkFixtureFingerprintContractTests(unittest.TestCase):
    def test_benchmark_fixture_is_explicitly_fingerprinted_for_all_targets(self):
        fixture = "backend/whisper_cpp/tests/fixtures/smoke-multilingual-16k-mono.wav"
        for platform_name, architecture in (
            ("linux", "x64"),
            ("linux", "ARM64"),
            ("windows", "x64"),
            ("windows", "ARM64"),
        ):
            with self.subTest(platform=platform_name, architecture=architecture):
                self.assertIn(
                    fixture,
                    MODULE.source_paths_for_target(platform_name, architecture),
                )



class LinuxComponentCacheSourceInventoryTests(unittest.TestCase):
    def test_linux_component_cache_controller_is_part_of_full_bundle_fingerprint(self):
        sources = MODULE.source_paths_for_target("linux", "x64")
        self.assertIn(".github/scripts/prepare-linux-worker-component.sh", sources)
        self.assertIn("rdt_connect/scripts/native_backend_component_cache.py", sources)

if __name__ == "__main__":
    unittest.main()
