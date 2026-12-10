#!/usr/bin/env python3
"""Regression tests for RDT Connect native artifact provenance."""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[3]
HELPER = ROOT / "rdt_connect" / "scripts" / "native_build_artifact.py"

SPEC = importlib.util.spec_from_file_location("native_build_artifact", HELPER)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Could not load native artifact provenance helper.")

MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
CHECK_RUST_TARGET_ENVIRONMENT = MODULE._rust_target_environment


class NativeArtifactManifestTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)

        fixtures = {
            ".github/workflows/actions.lock": "pinned actions\n",
            ".github/workflows/windows-port-check.yml": "name: Windows\n",
            ".github/workflows/linux-port-check.yml": "name: Linux\n",
            ".github/scripts/build-helper.py": "BUILD_HELPER = 1\n",
            "rdt_connect/src-tauri/Cargo.lock": "cargo lock fixture\n",
            "rdt_connect/package-lock.json": '{"lockfileVersion": 3}\n',
            "rdt_connect/.nvmrc": "24\n",
            "rdt_connect/scripts/native_build_artifact.py": "fixture helper\n",
            "backend/source.py": "BACKEND_INPUT = 1\n",
            "site/_headers": "/ { X-Test: 1 }\n",
            "assets/fixture.txt": "asset input\n",
            "licenses/third-party/LICENSE": "license input\n",
        }

        for relative, contents in fixtures.items():
            destination = self.root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(contents, encoding="utf-8")

        self._git("init")
        self._git("config", "user.name", "RDT CI Test")
        self._git("config", "user.email", "rdt-ci-test@example.invalid")
        self._git(
            "add",
            "--",
            ".github",
            "rdt_connect",
            "backend",
            "site",
            "assets",
            "licenses",
        )
        self._git("commit", "-m", "artifact provenance fixture")

        output_dir = self.root / "rdt_connect/src-tauri/target/release"
        output_dir.mkdir(parents=True, exist_ok=True)
        self.artifact = output_dir / "rdt-connect-desktop.exe"
        self.artifact.write_bytes(b"native executable fixture bytes")
        self.manifest_path = output_dir / "rdt-connect-desktop.exe.manifest.json"

        self.metadata = {
            "platform": "windows",
            "architecture": "x64",
            "rust_target": "x86_64-pc-windows-msvc",
            "build_marker": "3A01",
            "kind": "native-compile-check-no-installer",
            "workflow_file": ".github/workflows/windows-port-check.yml",
        }
        self.expected = {
            "platform": "windows",
            "architecture": "x64",
            "rust_target": "x86_64-pc-windows-msvc",
            "build_marker": "3A01",
            "kind": "native-compile-check-no-installer",
        }
        self.toolchain = {
            "python": "Python fixture",
            "rustc": "rustc fixture",
            "cargo": "cargo fixture",
            "node": "node fixture",
            "npm": "npm fixture",
        }
        self.runner = {
            "runner_os": "Windows",
            "runner_arch": "X64",
            "image_os": "windows-test",
            "image_version": "image-test",
            "system": "Windows",
            "release": "fixture-release",
            "machine": "AMD64",
        }

        tool_patch = patch.object(
            MODULE,
            "_toolchain_versions",
            return_value=self.toolchain,
        )
        runner_patch = patch.object(
            MODULE,
            "_runner_identity",
            return_value=self.runner,
        )
        tool_patch.start()
        runner_patch.start()
        self.addCleanup(tool_patch.stop)
        self.addCleanup(runner_patch.stop)
        self.target_environment = {
            "rustc_host": self.expected["rust_target"],
            "installed_targets": [self.expected["rust_target"]],
            "native_host_required": self.expected["platform"] == "linux",
        }
        target_patch = patch.object(
            MODULE,
            "_rust_target_environment",
            return_value=self.target_environment,
        )
        target_patch.start()
        self.addCleanup(target_patch.stop)

        # GitHub Actions exports the real workflow SHA. This fixture uses
        # a separate temporary Git repository, so do not bind its manifest
        # to the enclosing workflow's commit.
        github_sha_patch = patch.dict(MODULE.os.environ, {"GITHUB_SHA": ""})
        github_sha_patch.start()
        self.addCleanup(github_sha_patch.stop)

        manifest = MODULE.create_manifest(
            self.root,
            str(self.artifact),
            self.metadata,
        )
        MODULE.write_manifest(
            manifest,
            str(self.manifest_path),
            self.root,
        )

    def _git(self, *arguments):
        return subprocess.run(
            ["git", *arguments],
            cwd=str(self.root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    def _verify(self):
        return MODULE.verify_manifest(
            self.root,
            str(self.manifest_path),
            str(self.artifact),
            self.expected,
        )

    def test_matching_artifact_and_provenance_are_accepted(self):
        verified = self._verify()
        self.assertEqual(verified["schema"], MODULE.SCHEMA)
        self.assertEqual(verified["build"]["architecture"], "x64")
        self.assertEqual(
            verified["artifacts"][0]["sha256"],
            MODULE._hash_file(self.artifact),
        )

    def test_different_commit_invalidates_reuse_even_when_source_fingerprint_matches(self):
        self._git("commit", "--allow-empty", "-m", "different commit")
        with self.assertRaisesRegex(ValueError, "Commit SHA mismatch"):
            self._verify()

    def test_reuse_lineage_is_recorded_and_verified(self):
        metadata = dict(self.metadata)
        metadata.update({
            "reused_from_run_id": "12345",
            "reused_from_run_attempt": "2",
            "reused_from_artifact_id": "67890",
            "reused_from_artifact_name": "rdt-connect-windows-x64-compile-check-12345-2",
            "reused_from_manifest_sha256": "a" * 64,
            "reused_from_artifact_sha256": "b" * 64,
        })
        manifest = MODULE.create_manifest(self.root, str(self.artifact), metadata)
        MODULE.write_manifest(manifest, str(self.manifest_path), self.root)
        verified = self._verify()
        self.assertEqual(verified["reuse"]["run_id"], "12345")
        self.assertEqual(verified["reuse"]["run_attempt"], "2")
        self.assertEqual(verified["reuse"]["artifact_id"], "67890")
        self.assertEqual(verified["reuse"]["manifest_sha256"], "a" * 64)

    def test_incomplete_reuse_lineage_is_rejected(self):
        metadata = dict(self.metadata)
        metadata["reused_from_run_id"] = "12345"
        with self.assertRaisesRegex(ValueError, "Incomplete reused-artifact provenance"):
            MODULE.create_manifest(self.root, str(self.artifact), metadata)

    def test_changed_working_tree_source_invalidates_reuse(self):
        source = self.root / "backend/source.py"
        source.write_text("BACKEND_INPUT = 2\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Source fingerprint mismatch"):
            self._verify()

    def test_changed_github_build_script_invalidates_reuse(self):
        source = self.root / ".github/scripts/build-helper.py"
        source.write_text("BUILD_HELPER = 2\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Source fingerprint mismatch"):
            self._verify()

    def test_modified_artifact_is_rejected(self):
        self.artifact.write_bytes(b"tampered executable")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self._verify()

    def test_wrong_architecture_is_rejected(self):
        self.expected["architecture"] = "ARM64"
        with self.assertRaisesRegex(ValueError, "Build metadata mismatch for architecture"):
            self._verify()

    def test_changed_toolchain_invalidates_reuse(self):
        different = dict(self.toolchain)
        different["rustc"] = "different rustc"
        with patch.object(MODULE, "_toolchain_versions", return_value=different):
            with self.assertRaisesRegex(ValueError, "Toolchain mismatch"):
                self._verify()

    def test_changed_runner_invalidates_reuse(self):
        different = dict(self.runner)
        different["image_version"] = "different-image"
        with patch.object(MODULE, "_runner_identity", return_value=different):
            with self.assertRaisesRegex(ValueError, "Runner environment mismatch"):
                self._verify()




class RustTargetEnvironmentTests(unittest.TestCase):
    def test_native_runner_host_mismatch_is_rejected(self):
        with patch.object(
            MODULE,
            "_capture_command",
            side_effect=[
                "rustc fixture\nhost: aarch64-unknown-linux-gnu",
                "x86_64-unknown-linux-gnu",
            ],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Native Rust host target mismatch",
            ):
                CHECK_RUST_TARGET_ENVIRONMENT(
                    "x86_64-unknown-linux-gnu",
                    require_native_host=True,
                )

    def test_missing_installed_target_is_rejected(self):
        with patch.object(
            MODULE,
            "_capture_command",
            side_effect=[
                "rustc fixture\nhost: x86_64-unknown-linux-gnu",
                "aarch64-unknown-linux-gnu",
            ],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Required Rust target is not installed",
            ):
                CHECK_RUST_TARGET_ENVIRONMENT(
                    "x86_64-unknown-linux-gnu",
                    require_native_host=True,
                )

    def test_matching_native_target_is_recorded(self):
        with patch.object(
            MODULE,
            "_capture_command",
            side_effect=[
                "rustc fixture\nhost: x86_64-unknown-linux-gnu",
                "x86_64-unknown-linux-gnu\naarch64-unknown-linux-gnu",
            ],
        ):
            result = CHECK_RUST_TARGET_ENVIRONMENT(
                "x86_64-unknown-linux-gnu",
                require_native_host=True,
            )
        self.assertEqual(result["rustc_host"], "x86_64-unknown-linux-gnu")
        self.assertEqual(
            result["installed_targets"],
            ["aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu"],
        )
        self.assertTrue(result["native_host_required"])

    def test_windows_cross_target_only_requires_installation(self):
        with patch.object(
            MODULE,
            "_capture_command",
            side_effect=[
                "rustc fixture\nhost: aarch64-pc-windows-msvc",
                "x86_64-pc-windows-msvc",
            ],
        ):
            result = CHECK_RUST_TARGET_ENVIRONMENT(
                "x86_64-pc-windows-msvc",
                require_native_host=False,
            )
        self.assertEqual(result["rustc_host"], "aarch64-pc-windows-msvc")
        self.assertEqual(
            result["installed_targets"],
            ["x86_64-pc-windows-msvc"],
        )
        self.assertFalse(result["native_host_required"])


if __name__ == "__main__":
    unittest.main()
